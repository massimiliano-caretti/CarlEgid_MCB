"""
Tone and emotions, OPT-IN and never a diagnosis: hurry and tiredness noticed to adapt the STYLE of the answers.

text_cues(text, moment) (presence.tone_from_text): words of hurry ("in fretta", "quick", "asap", "sono in ritardo")
and of tiredness ("sono stanco", "ho sonno", "exhausted"), plus the hour (late night adds a little weight to
tiredness words, never on its own). A score 0..1 per state from fixed rule weights and the style it suggests
("short answers, the essential first" / "gentle, one thing at a time").

affect_cues(text) (never used by the style rules above): words of distress ("sono triste", "mi sento giù", "I'm
worried", "stressed") and of playfulness or joy ("ahah", "lol", "just kidding", "che bello", "great news"), scored the
same way; the answers' style rules (text_cues, note_lines) are unchanged.

voice_measures(path) (presence.tone_from_voice; needs parselmouth = Praat): pitch mean and spread, loudness,
voiced share, voiced onsets per second (a speaking-rate proxy) COMPUTED from the recording. voice_cues() compares
them only with the user's OWN baseline (at least presence.voice_baseline_samples earlier samples, kept in
<data_dir>/presence/voice/<user>.json): a measure is "different" when it is outside the baseline mean by more than
CHANGE_SDS of its spread, so no threshold is tuned for one voice or one microphone. Without a baseline: the measures
only, no cue.
"""

from __future__ import annotations

import json
import re
import statistics
from datetime import datetime
from pathlib import Path
from typing import Any

from engine.core.i18n import mark
from engine.domains.everyday.presence import cue_words
from engine.storage.output_names import free_file

DISCLAIMER = "A cue from the words / voice to adapt the style, not a diagnosis of how the user feels."
# The cue lists (R15.4: English here, each language's own phrases in its catalog; syntax: cue_words.py)
HURRY = mark("quick|quickly|hurry|asap|in a rush|no time|i'm late|im late|short answer")
TIRED = mark("tired|exhausted|sleepy|worn out|long day|slept badly|slept (very) little|slept (so) little|"
             "barely slept|hardly slept|didn't sleep|did not sleep|didnt sleep|"
             "couldn't sleep|could not sleep|bad night|short night|sleepless night")   # live 2026-10-27: a short night
UPSET = mark("i'm (so) sad|im (so) sad|i'm (so) upset|im (so) upset|i'm (so) worried|im (so) worried|i'm (so) anxious|"
             "im (so) anxious|i'm (so) stressed|im (so) stressed|i'm (so) frustrated|im (so) frustrated|i'm (so) angry|"
             "im (so) angry|i'm (so) depressed|im (so) depressed|i feel down|i feel awful|i feel terrible|"
             "i feel lonely|an awful day|a terrible day|a horrible day|i can't take it|i cant take it")
PLAYFUL_WORDS = mark("lol|lmao|just kidding|yay|great news|i'm (so) happy|im (so) happy")
# Laughter, a laughing emoji or a smiley: the same in every language
PLAYFUL = re.compile(r"\b(?:a?haha+h?|ahah+|eheh+)\b"
                     "|[\U0001F602\U0001F604\U0001F601\U0001F606\U0001F923\U0001F61C\U0001F609]"
                     r"|(?<!\w)[:;]-?[)D](?!\w)", re.IGNORECASE)
WEIGHT_PER_MATCH = 0.5
LATE_HOURS = (0, 1, 2, 3, 4)
LATE_BONUS = 0.2
CHANGE_SDS = 1.5
SUPPORTED_AUDIO = {".wav", ".aiff", ".aif", ".flac", ".mp3"}       # read by Praat itself; others through FFmpeg


def text_cues(text: str, moment: datetime | None = None) -> dict[str, Any]:
    hurry, tired = cue_words.found(HURRY, text), cue_words.found(TIRED, text)
    hurry_score = min(1.0, WEIGHT_PER_MATCH * len(hurry))
    tired_score = min(1.0, WEIGHT_PER_MATCH * len(tired))
    if tired and moment is not None and moment.hour in LATE_HOURS:
        tired_score = min(1.0, tired_score + LATE_BONUS)
    style = []
    if hurry_score >= WEIGHT_PER_MATCH:
        style.append("short answers, the essential first, no digressions")
    if tired_score >= WEIGHT_PER_MATCH:
        style.append("gentle and simple, one thing at a time")
    return {"hurry": round(hurry_score, 2), "tired": round(tired_score, 2), "signals": hurry + tired,
            "style": "; ".join(style), "note": DISCLAIMER}


def affect_cues(text: str) -> dict[str, Any]:
    """
    Distress and playfulness in the words of a message, for CarlEgid's self only (0..1 each, WEIGHT_PER_MATCH per
    match): {"upset", "playful"}. Never a diagnosis, never shown to the person; the matched words are not kept.
    """
    upset = len(cue_words.found(UPSET, text))
    playful = len(cue_words.found(PLAYFUL_WORDS, text)) + len(PLAYFUL.findall(text or ""))
    return {"upset": round(min(1.0, WEIGHT_PER_MATCH * upset), 2),
            "playful": round(min(1.0, WEIGHT_PER_MATCH * playful), 2)}


def note_lines(cues: dict) -> list[str]:
    if not cues.get("style"):
        return []
    return [f"- Style for this answer: {cues['style']} (words: {', '.join(cues['signals'][:4])}). Never comment on "
            "the user's state: only adapt the style."]


# --------------------------------------------------------------------------- #
# Voice
# --------------------------------------------------------------------------- #

def _wav_for(path: Path, scratch: Path) -> Path:
    """Praat reads WAV / AIFF / FLAC / MP3; other recordings (WebM, Ogg, M4A) are converted with FFmpeg first."""
    if path.suffix.lower() in SUPPORTED_AUDIO:
        return path
    from engine.core.platform import processes, program_paths

    ffmpeg = program_paths.which("ffmpeg")
    if not ffmpeg:
        raise ValueError(f"{path.suffix} recordings need FFmpeg to be converted (not installed)")
    scratch.mkdir(parents=True, exist_ok=True)
    # a NEW file (never an existing one: -n refuses to overwrite, the name is free when chosen)
    target = free_file(scratch, f"{path.stem}_tone", ".wav", mkdir=False)
    import subprocess

    try:
        processes.run([ffmpeg, "-n", "-loglevel", "error", "-i", str(path), "-ac", "1", "-ar", "16000", str(target)],
                      check=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise ValueError("FFmpeg did not convert the recording within 120 s") from None
    except (subprocess.CalledProcessError, OSError) as exc:
        raise ValueError(f"FFmpeg could not convert the recording ({type(exc).__name__})") from None
    return target


def voice_measures(path: Path, scratch: Path | None = None) -> dict[str, float]:
    """Pitch, loudness and rhythm of a recording, computed by Praat (parselmouth)."""
    import numpy
    import parselmouth

    if scratch is None:                                 # never next to the user's recording
        import tempfile

        scratch = Path(tempfile.mkdtemp(prefix="carlegid_tone_"))
    source = _wav_for(Path(path), scratch)
    sound = parselmouth.Sound(str(source))
    duration = float(sound.get_total_duration())
    if duration < 1.0:
        raise ValueError("the recording is shorter than one second")
    frequency = sound.to_pitch().selected_array["frequency"]
    voiced = frequency[frequency > 0]
    if voiced.size < 10:
        raise ValueError("no voice found in the recording")
    intensity = sound.to_intensity().values.flatten()
    flags = (frequency > 0).astype(int)
    onsets = int(numpy.sum(numpy.diff(flags) == 1)) + int(flags[0] == 1)
    return {"duration_s": round(duration, 2), "pitch_mean_hz": round(float(numpy.mean(voiced)), 1),
            "pitch_sd_hz": round(float(numpy.std(voiced)), 1),
            "loudness_db": round(float(numpy.mean(intensity)), 1),
            "voiced_share": round(float(voiced.size / max(frequency.size, 1)), 3),
            "onsets_per_s": round(onsets / duration, 2)}


class VoiceBaseline:
    """The user's own voice samples (measures only, no audio), the reference of every voice cue."""
    MAX_SAMPLES = 50

    def __init__(self, path: Path):
        self.path = Path(path)

    def samples(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return [s for s in data.get("samples", []) if isinstance(s, dict)]
        except (OSError, ValueError):
            return []

    def add(self, measures: dict) -> int:
        samples = (self.samples() + [measures])[-self.MAX_SAMPLES:]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"samples": samples}, indent=1), encoding="utf-8")
        return len(samples)


MEASURE_WORDS = {"pitch_mean_hz": ("lower pitch", "higher pitch"), "pitch_sd_hz": ("flatter intonation",
                                                                                   "livelier intonation"),
                 "loudness_db": ("quieter", "louder"), "onsets_per_s": ("slower speech", "faster speech")}


def voice_cues(measures: dict, samples: list[dict], minimum: int) -> dict[str, Any]:
    """Each measure compared with the user's baseline (mean +- CHANGE_SDS spreads); no cue below `minimum` samples."""
    if len(samples) < max(int(minimum), 2):
        return {"baseline_samples": len(samples), "needed": max(int(minimum), 2), "differences": [],
                "note": "No baseline yet: only the measures, no cue. " + DISCLAIMER}
    differences = []
    for key, (lower, higher) in MEASURE_WORDS.items():
        values = [float(s[key]) for s in samples if isinstance(s.get(key), (int, float))]
        if len(values) < 2 or key not in measures:
            continue
        mean, spread = statistics.fmean(values), statistics.stdev(values)
        if spread <= 0:
            continue
        distance = (float(measures[key]) - mean) / spread
        if abs(distance) > CHANGE_SDS:
            differences.append({"measure": key, "value": measures[key], "baseline_mean": round(mean, 2),
                                "spreads": round(distance, 2), "reads_as": higher if distance > 0 else lower})
    tired = {d["reads_as"] for d in differences} & {"lower pitch", "quieter", "slower speech", "flatter intonation"}
    hurry = {d["reads_as"] for d in differences} & {"faster speech"}
    style = ("gentle and simple, one thing at a time" if len(tired) >= 2 else
             "short answers, the essential first" if hurry else "")
    return {"baseline_samples": len(samples), "differences": differences, "style": style, "note": DISCLAIMER}
