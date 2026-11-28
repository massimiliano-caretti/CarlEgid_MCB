"""
How analyze_video watches and listens (the owner, 2026-10-27: "analyse a video, its images AND its audio"), as the
long-video systems do (Neptune 2024, Chapter-Llama 2025, VSI 2025): the shots and the speech decide WHERE to look,
only those frames are described, and the model gets one script with times, what is seen, said and heard.

  scene_cuts      the shot boundaries (ffmpeg's scene score; reference frames only: measured 38 of 38 cuts of a
                  sketch, none false, 1.8x faster than decoding every frame)
  pick_moments    one frame in the middle of each shot, the longest shots when they are more than the budget, the
                  longest stretches split when they are fewer (the frame budget of the tool is unchanged)
  sound_events    music and sounds besides speech: CED-tiny (Dinkel et al. 2023, AudioSet mAP 48.1, 5.5M params,
                  ONNX on the CPU: 86 s of audio in 0.65 s), 10-s windows, equal neighbours joined
  weave           the timeline: [mm:ss] SEEN / SAID / SOUNDS lines in time order

Each part is chosen by settings.video (off = analyze_video as before).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import subprocess
from pathlib import Path

from engine.core.platform import os_support
from engine.tools.code.execution import run_process

logger = logging.getLogger(__name__)

MIN_SHOT_S = 0.5                 # a shorter "shot" is a flash or a transition: never a frame of its own
SOUND_RATE = 16000               # CED's input: mono float waveform at 16 kHz
SOUND_WINDOW_S = 10              # AudioSet clips are 10 s
SOUND_BATCH = 16                 # windows per ONNX run
SOUNDS_PER_WINDOW = 3
# The speech itself is in the transcript and silence is no event: these labels add nothing to it
UNTOLD_LABELS = {"Silence", "Speech", "Male speech, man speaking", "Female speech, woman speaking",
                 "Child speech, kid speaking", "Conversation", "Narration, monologue", "Male speech", "Female speech",
                 "Child speech", "Narration", "Speech synthesizer"}
_PTS = re.compile(r"pts_time:([0-9.]+)")


def stamp(seconds: float) -> str:
    return f"{int(seconds // 60):02d}:{int(seconds % 60):02d}"


# ---------------------------------------------------------------------------
# Shots and frames
# ---------------------------------------------------------------------------

async def scene_cuts(path: Path, workspace: Path, threshold: float, scratch: Path, timeout_s: float = 1800) -> list[float]:
    """Times (s) of the shot boundaries; [] when ffmpeg fails (the frames then keep the fixed steps)."""
    report = scratch / "scenes.txt"
    code, output = await run_process(
        [os_support.program("ffmpeg"), "-hide_banner", "-nostats", "-skip_frame", "noref", "-i", str(path), "-an",
         "-vf", f"scale=160:-2,select='gt(scene,{threshold})',metadata=mode=print:file={report.name}",
         "-f", "null", "-"], scratch, timeout_s)
    if code != 0 or not report.exists():
        logger.info("Scene cuts not found (%s): %s", code, output[-200:])
        return []
    return sorted({round(float(value), 3) for value in _PTS.findall(report.read_text(errors="replace"))})


def pick_moments(duration: float, cuts: list[float], budget: int) -> list[float]:
    """The times of the frames to describe: the middle of the chosen shots (see the module docstring), in time order."""
    if budget <= 0 or duration <= 0:
        return []
    bounds = [0.0] + [cut for cut in sorted(cuts) if 0.0 < cut < duration] + [duration]
    shots = [(start, end) for start, end in zip(bounds, bounds[1:]) if end - start >= MIN_SHOT_S] or [(0.0, duration)]
    while len(shots) < budget:                   # fewer shots than frames: the longest stretch is split in two
        longest = max(range(len(shots)), key=lambda index: (shots[index][1] - shots[index][0], -index))
        start, end = shots[longest]
        if end - start < 2 * MIN_SHOT_S:
            break
        middle = (start + end) / 2
        shots[longest:longest + 1] = [(start, middle), (middle, end)]
    if len(shots) > budget:                      # more shots than frames: the ones on screen longest
        shots = sorted(sorted(shots, key=lambda shot: (shot[0] - shot[1], shot[0]))[:budget])
    return [round((start + end) / 2, 2) for start, end in shots]


# ---------------------------------------------------------------------------
# Sounds
# ---------------------------------------------------------------------------

def sound_model_dir(settings) -> Path:
    configured = str(getattr(settings.video, "sound_model_dir", "") or "").strip()
    return Path(configured).expanduser() if configured else Path(settings.paths.models_dir) / "ced-tiny"


def sound_model_present(settings) -> bool:
    folder = sound_model_dir(settings)
    return (folder / "model.onnx").is_file() and (folder / "config.json").is_file()


def _decode_audio(path: Path, max_s: float) -> bytes:
    command = [os_support.program("ffmpeg"), "-v", "error", "-t", f"{max_s:.0f}", "-i", str(path), "-vn", "-ac", "1",
               "-ar", str(SOUND_RATE), "-f", "f32le", "-"]
    return subprocess.run(command, capture_output=True, timeout=max(120.0, max_s / 4), check=False).stdout


def tag_sounds(folder: Path, pcm: bytes, min_score: float) -> list[tuple[float, float, list[str]]]:
    """[(start s, end s, labels)] of the 10-s windows with a sound besides speech (blocking: call it in a thread)."""
    import numpy as np
    import onnxruntime as ort

    wave = np.frombuffer(pcm[:len(pcm) - len(pcm) % 4], dtype=np.float32)
    if wave.size < SOUND_RATE:
        return []
    labels = json.loads((folder / "config.json").read_text())["id2label"]
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    session = ort.InferenceSession(str(folder / "model.onnx"), options, providers=["CPUExecutionProvider"])
    size = SOUND_RATE * SOUND_WINDOW_S
    windows = [wave[start:start + size] for start in range(0, wave.size, size)]
    windows = [np.pad(window, (0, size - window.size)) for window in windows if window.size >= SOUND_RATE]
    found = []
    for first in range(0, len(windows), SOUND_BATCH):
        scores = session.run(None, {session.get_inputs()[0].name: np.stack(windows[first:first + SOUND_BATCH])})[0]
        for offset, row in enumerate(scores):
            index = first + offset
            named = [labels[str(j)] for j in np.argsort(row)[::-1]
                     if row[j] >= min_score and labels[str(j)] not in UNTOLD_LABELS][:SOUNDS_PER_WINDOW]
            if named:
                start = index * SOUND_WINDOW_S
                found.append((float(start), float(min(start + SOUND_WINDOW_S, wave.size / SOUND_RATE)), named))
    return join_equal(found)


def join_equal(found: list[tuple[float, float, list[str]]]) -> list[tuple[float, float, list[str]]]:
    """Neighbouring windows with the same sounds become one span."""
    joined: list[tuple[float, float, list[str]]] = []
    for start, end, named in found:
        if joined and joined[-1][1] >= start and set(joined[-1][2]) == set(named):
            joined[-1] = (joined[-1][0], end, joined[-1][2])
        else:
            joined.append((start, end, list(named)))
    return joined


async def sound_events(path: Path, settings) -> list[tuple[float, float, list[str]]]:
    """The sounds of the video, [] without the model or on any failure (the sounds are an addition, never an error)."""
    if not sound_model_present(settings):
        return []
    try:
        pcm = await asyncio.to_thread(_decode_audio, path, float(settings.video.sound_max_s))
        return await asyncio.to_thread(tag_sounds, sound_model_dir(settings), pcm, float(settings.video.sound_min_score))
    except Exception as exc:
        logger.warning("Sounds of the video not heard: %s", exc)
        return []


# ---------------------------------------------------------------------------
# The timeline
# ---------------------------------------------------------------------------

def weave(frames: list[tuple[float, str]], speech: list[tuple[float, float, str]],
          sounds: list[tuple[float, float, list[str]]], max_speech_chars: int) -> tuple[str, bool]:
    """(timeline text, speech cut): every line [mm:ss] SEEN / SAID / SOUNDS in time order (frames first at a tie)."""
    lines: list[tuple[float, int, str]] = []
    for moment, text in frames:
        lines.append((moment, 0, f"[{stamp(moment)}] SEEN: {' '.join(text.split())}"))
    for start, end, named in sounds:
        lines.append((start, 1, f"[{stamp(start)}-{stamp(end)}] SOUNDS: {', '.join(named)}"))
    used, cut = 0, False
    for start, _, text in speech:
        text = " ".join(text.split())
        if used + len(text) > max_speech_chars:
            cut = True
            break
        used += len(text)
        lines.append((start, 2, f"[{stamp(start)}] SAID: “{text}”"))
    return "\n".join(line for _, _, line in sorted(lines, key=lambda item: (item[0], item[1]))), cut


__all__ = ["join_equal", "pick_moments", "scene_cuts", "sound_events", "sound_model_present", "stamp", "tag_sounds",
           "weave"]
