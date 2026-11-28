"""
Practice and production through free programs (the numbers they print are what the tools report):

  ffmpeg        slow down / speed up and change key (its rubberband filter = the Rubber Band library, the best free
                time-stretcher, when the build has it; else atempo for the speed and resampling + atempo for the
                key, plainly reported), loop a section, loudness (EBU R128 / ITU-R BS.1770 integrated LUFS, true
                peak, range) and two-pass normalisation to a platform target, clean-up / mix chains (high-pass,
                FFT denoiser, de-click, de-clip, parametric EQ, compressor, simple echo-reverb, limiter)
  click track   a metronome WAV generated here (accented first beat)
  Demucs        stems (vocals / drums / bass / other, or vocals + accompaniment for karaoke), run by the agent's
                Python when installed and its model is already on disk (never downloaded by CarlEgid)
  Basic Pitch   audio -> MIDI (its model ships inside the package)
  Chromaprint   fpcalc fingerprints: song identification (with AcoustID, online, consent) and duplicates offline
Commands are built here and run by the tools inside the task sandbox (network off, inputs readable, the outputs
folder writable); outputs are always NEW files.
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import wave
from functools import lru_cache
from pathlib import Path

import numpy as np

from engine.domains.arts.music import MusicError

PLATFORM_TARGETS = {          # integrated loudness (LUFS) the platforms normalise to (published references)
    "spotify": -14.0, "youtube": -14.0, "apple_music": -16.0, "amazon_music": -14.0, "tidal": -14.0,
    "deezer": -15.0, "soundcloud": -14.0, "podcast": -16.0, "ebu_r128": -23.0, "atsc_a85": -24.0,
}
TRUE_PEAK_DB = -1.0
CODECS = {".wav": ["-c:a", "pcm_s24le"], ".flac": ["-c:a", "flac"], ".mp3": ["-c:a", "libmp3lame", "-b:a", "320k"],
          ".m4a": ["-c:a", "aac", "-b:a", "256k"], ".ogg": ["-c:a", "libvorbis", "-q:a", "6"],
          ".opus": ["-c:a", "libopus", "-b:a", "192k"], ".aiff": ["-c:a", "pcm_s24be"]}
DENOISE = {"light": 6, "medium": 12, "strong": 20}
WORK_RATE = 44100
DEMUCS_MODEL = "htdemucs"
DEMUCS_SIGNATURE = "955717e8-8726e21a.th"      # the htdemucs weights in torch's hub cache


# --------------------------------------------------------------------------- #
# ffmpeg helpers
# --------------------------------------------------------------------------- #

@lru_cache(maxsize=8)
def ffmpeg_filters(ffmpeg: str) -> frozenset[str]:
    try:
        run = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=30,
                             check=False)
    except (OSError, subprocess.TimeoutExpired):
        return frozenset()
    names = set()
    for line in run.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3 and "->" in parts[2]:
            names.add(parts[1])
    return frozenset(names)


def base_command(ffmpeg: str, source: Path, start: float | None = None, end: float | None = None) -> list[str]:
    command = [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-n"]
    if start is not None:
        command += ["-ss", f"{float(start):.3f}"]
    if end is not None:
        command += ["-to", f"{float(end):.3f}"]
    return command + ["-i", str(source), "-vn"]


def output_args(target: Path) -> list[str]:
    codec = CODECS.get(target.suffix.lower())
    if codec is None:
        raise MusicError(f"output format {target.suffix} not supported (use {', '.join(CODECS)})")
    return [*codec, str(target)]


def _atempo_chain(factor: float) -> list[str]:
    steps = []
    while factor < 0.5:
        steps.append("atempo=0.5")
        factor /= 0.5
    while factor > 2.0:
        steps.append("atempo=2.0")
        factor /= 2.0
    steps.append(f"atempo={factor:.6f}")
    return steps


def tempo_pitch_filters(filters: frozenset[str], tempo: float = 1.0, semitones: float = 0.0,
                        preserve_formants: bool = False) -> tuple[list[str], str]:
    """(audio filters, engine used) to play at `tempo` x speed and `semitones` higher, pitch and speed independent."""
    if not 0.25 <= tempo <= 4.0:
        raise MusicError("tempo must be between 0.25 and 4 (1 = unchanged, 0.75 = 75% speed)")
    if abs(semitones) > 24:
        raise MusicError("semitones must be within -24..24")
    if tempo == 1.0 and semitones == 0:
        return [], "none"
    ratio = 2.0 ** (semitones / 12.0)
    if "rubberband" in filters:
        option = f"rubberband=tempo={tempo:.6f}:pitch={ratio:.6f}:pitchq=quality"
        if preserve_formants:
            option += ":formant=preserved"
        return [option], "Rubber Band (ffmpeg rubberband filter)"
    chain = [f"aresample={WORK_RATE}"]
    if semitones:
        chain += [f"asetrate={WORK_RATE * ratio:.3f}", f"aresample={WORK_RATE}"]
        chain += _atempo_chain(tempo / ratio)
    else:
        chain += _atempo_chain(tempo)
    return chain, "ffmpeg atempo (+ resampling for the key): lower quality than Rubber Band"


def practice_command(ffmpeg: str, source: Path, target: Path, filters: frozenset[str], tempo: float = 1.0,
                     semitones: float = 0.0, start: float | None = None, end: float | None = None,
                     repeat: int = 1, preserve_formants: bool = False) -> tuple[list[str], str]:
    if start is not None and end is not None and end <= start:
        raise MusicError("end must come after start")
    repeat = max(1, min(50, int(repeat or 1)))
    chain, engine = tempo_pitch_filters(filters, tempo, semitones, preserve_formants)
    if repeat > 1:
        if start is None or end is None:
            raise MusicError("a loop needs start and end (seconds)")
        size = int(math.ceil((end - start) * WORK_RATE)) + 1
        chain = [f"aresample={WORK_RATE}", f"aloop=loop={repeat - 1}:size={size}", *chain]
    command = base_command(ffmpeg, source, start, end)
    if chain:
        command += ["-af", ",".join(chain)]
    return command + output_args(target), engine


# --------------------------------------------------------------------------- #
# Loudness
# --------------------------------------------------------------------------- #

def platform_target(platform: str | None, lufs: float | None, default: float) -> tuple[float, str]:
    if lufs is not None:
        value = float(lufs)
        if not -40.0 <= value <= -5.0:
            raise MusicError("the loudness target must be between -40 and -5 LUFS")
        return value, f"{value:g} LUFS"
    if platform:
        key = platform.strip().lower().replace(" ", "_").replace("-", "_")
        if key not in PLATFORM_TARGETS:
            raise MusicError(f"unknown platform '{platform}' (known: {', '.join(PLATFORM_TARGETS)})")
        return PLATFORM_TARGETS[key], f"{key} ({PLATFORM_TARGETS[key]:g} LUFS)"
    return float(default), f"{float(default):g} LUFS (music.loudness_target_lufs)"


def measure_command(ffmpeg: str, source: Path, target_lufs: float = -14.0, chain: list[str] | None = None) -> list[str]:
    """First loudnorm pass (measurement only; `chain` = filters applied before measuring)."""
    loudnorm = f"loudnorm=I={target_lufs:g}:TP={TRUE_PEAK_DB:g}:LRA=11:print_format=json"
    return [ffmpeg, "-nostdin", "-hide_banner", "-i", str(source), "-vn", "-af", ",".join([*(chain or []), loudnorm]),
            "-f", "null", "-"]


def parse_loudnorm(stderr: str) -> dict:
    """The JSON block loudnorm prints at the end."""
    start = stderr.rfind("{")
    end = stderr.rfind("}")
    if start < 0 or end < start:
        raise MusicError("ffmpeg printed no loudness measurement: " + stderr.strip()[-300:])
    try:
        data = json.loads(stderr[start:end + 1])
    except json.JSONDecodeError as exc:
        raise MusicError(f"loudness measurement not readable: {exc}") from exc
    return data


def loudness_report(data: dict) -> dict:
    def number(key: str) -> float | None:
        try:
            value = float(data[key])
        except (KeyError, TypeError, ValueError):
            return None
        return value if math.isfinite(value) else None

    return {"integrated_lufs": number("input_i"), "true_peak_dbtp": number("input_tp"),
            "loudness_range_lu": number("input_lra"), "threshold_lufs": number("input_thresh")}


def normalise_filter(measured: dict, target_lufs: float) -> str:
    keys = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    if any(k not in measured for k in keys):
        raise MusicError("the first loudness pass did not return every value")
    return (f"loudnorm=I={target_lufs:g}:TP={TRUE_PEAK_DB:g}:LRA=11:measured_I={measured['input_i']}:"
            f"measured_TP={measured['input_tp']}:measured_LRA={measured['input_lra']}:"
            f"measured_thresh={measured['input_thresh']}:offset={measured['target_offset']}:linear=true:"
            "print_format=json")


# --------------------------------------------------------------------------- #
# Clean-up / mix chain
# --------------------------------------------------------------------------- #

def _number(options: dict, key: str, low: float, high: float, default: float | None = None) -> float | None:
    value = options.get(key, default)
    if value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise MusicError(f"{key} must be a number") from None
    if not low <= value <= high:
        raise MusicError(f"{key} must be between {low:g} and {high:g}")
    return value


def process_filters(options: dict, filters: frozenset[str]) -> list[str]:
    """ffmpeg filters of a clean-up / mix chain, in the usual order (repair, tone, dynamics, space, limit)."""
    chain = []
    if (value := _number(options, "highpass_hz", 10, 1000)) is not None:
        chain.append(f"highpass=f={value:g}")
    if (value := _number(options, "lowpass_hz", 1000, 22000)) is not None:
        chain.append(f"lowpass=f={value:g}")
    if options.get("declick"):
        chain.append("adeclick")
    if options.get("declip"):
        chain.append("adeclip")
    if options.get("denoise"):
        level = str(options["denoise"]).lower()
        if level not in DENOISE:
            raise MusicError("denoise must be light, medium or strong")
        chain.append(f"afftdn=nr={DENOISE[level]}:nf=-40")
    for band in options.get("eq") or []:
        if not isinstance(band, dict):
            raise MusicError("eq is a list of {freq_hz, gain_db, q}")
        freq = _number(band, "freq_hz", 20, 20000)
        gain = _number(band, "gain_db", -24, 24, 0.0)
        q = _number(band, "q", 0.1, 20, 1.0)
        if freq is None:
            raise MusicError("every eq band needs freq_hz")
        chain.append(f"equalizer=f={freq:g}:t=q:w={q:g}:g={gain:g}")
    compress = options.get("compress")
    if compress is not None and compress is not False:             # {} or true = the default settings
        compress = compress if isinstance(compress, dict) else {}
        threshold = _number(compress, "threshold_db", -60, 0, -18.0)
        ratio = _number(compress, "ratio", 1, 20, 3.0)
        attack = _number(compress, "attack_ms", 0.01, 2000, 10.0)
        release = _number(compress, "release_ms", 0.01, 9000, 120.0)
        makeup = _number(compress, "makeup_db", 0, 24, 0.0)
        chain.append(f"acompressor=threshold={10 ** (threshold / 20):.6f}:ratio={ratio:g}:attack={attack:g}:"
                     f"release={release:g}:makeup={10 ** (makeup / 20):.6f}")
    reverb = options.get("reverb")
    if reverb:
        size = str(reverb if isinstance(reverb, str) else "room").lower()
        delays = {"room": "40|70", "hall": "90|160|250", "plate": "25|45|70"}.get(size)
        if delays is None:
            raise MusicError("reverb must be room, hall or plate")
        decays = "|".join(f"{0.35 / (i + 1):.2f}" for i in range(delays.count("|") + 1))
        chain.append(f"aecho=0.85:0.8:{delays}:{decays}")
    if (value := _number(options, "limit_db", -12, 0)) is not None:
        chain.append(f"alimiter=limit={10 ** (value / 20):.6f}:level=disabled")
    missing = [f.split("=")[0] for f in chain if f.split("=")[0] not in filters] if filters else []
    if missing:
        raise MusicError(f"this ffmpeg build lacks the filter(s): {', '.join(missing)}")
    if not chain:
        raise MusicError("nothing to do: give highpass_hz, denoise, declick, eq, compress, reverb or limit_db")
    return chain


# --------------------------------------------------------------------------- #
# Click track
# --------------------------------------------------------------------------- #

def click_track(target: Path, bpm: float, beats_per_bar: int = 4, bars: int = 8, rate: int = 44100,
                subdivision: int = 1) -> dict:
    if not 20 <= bpm <= 400:
        raise MusicError("bpm must be between 20 and 400")
    beats_per_bar = max(1, min(16, int(beats_per_bar)))
    bars = max(1, min(500, int(bars)))
    subdivision = max(1, min(4, int(subdivision)))
    beat_s = 60.0 / bpm
    total = int(round(bars * beats_per_bar * beat_s * rate)) + rate // 4
    signal = np.zeros(total, dtype=np.float32)
    length = int(0.03 * rate)
    t = np.arange(length) / rate
    envelope = np.exp(-t * 120.0)
    for index in range(bars * beats_per_bar * subdivision):
        start = int(round(index * beat_s / subdivision * rate))
        if index % (beats_per_bar * subdivision) == 0:
            tone, level = 1600.0, 0.9
        elif index % subdivision == 0:
            tone, level = 1000.0, 0.6
        else:
            tone, level = 800.0, 0.3
        piece = (level * np.sin(2 * np.pi * tone * t) * envelope).astype(np.float32)
        end = min(total, start + length)
        signal[start:end] += piece[:end - start]
    pcm = (np.clip(signal, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(str(target), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm.tobytes())
    return {"bpm": bpm, "beats_per_bar": beats_per_bar, "bars": bars, "subdivision": subdivision,
            "duration_s": round(total / rate, 2)}


# --------------------------------------------------------------------------- #
# Demucs, Basic Pitch, Chromaprint
# --------------------------------------------------------------------------- #

def torch_checkpoints() -> Path:
    home = os.environ.get("TORCH_HOME") or os.path.join(os.environ.get("XDG_CACHE_HOME") or
                                                        os.path.expanduser("~/.cache"), "torch")
    return Path(home) / "hub" / "checkpoints"


def demucs_model_present() -> bool:
    return (torch_checkpoints() / DEMUCS_SIGNATURE).is_file()


def demucs_command(python: str, source: Path, folder: Path, two_stems: bool) -> list[str]:
    command = [python, "-m", "demucs", "-n", DEMUCS_MODEL, "-o", str(folder)]
    if two_stems:
        command.append("--two-stems=vocals")
    return command + [str(source)]


def demucs_outputs(folder: Path, source: Path) -> list[Path]:
    stems = folder / DEMUCS_MODEL / source.stem
    return sorted(stems.glob("*.wav")) if stems.is_dir() else []


BASIC_PITCH_CODE = "import sys; from basic_pitch.predict import main; sys.argv[0] = 'basic-pitch'; main()"


def basic_pitch_command(python: str, source: Path, folder: Path) -> list[str]:
    return [python, "-c", BASIC_PITCH_CODE, str(folder), str(source)]


def fpcalc_command(fpcalc: str, source: Path, raw: bool = False) -> list[str]:
    return [fpcalc, *(["-raw"] if raw else []), "-json", str(source)]


def parse_fpcalc(stdout: str) -> dict:
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        raise MusicError("fpcalc printed no fingerprint: " + stdout.strip()[-200:]) from None
    if "fingerprint" not in data:
        raise MusicError("fpcalc printed no fingerprint")
    return data


def fingerprint_similarity(a: list[int], b: list[int], max_offset: int = 12) -> float:
    """1 - bit error rate of two raw Chromaprint fingerprints at their best offset (1.0 = identical)."""
    if not a or not b:
        return 0.0
    first = np.asarray(a, dtype=np.int64) & 0xFFFFFFFF
    second = np.asarray(b, dtype=np.int64) & 0xFFFFFFFF
    best = 0.0
    for offset in range(-max_offset, max_offset + 1):
        x = first[max(0, offset):]
        y = second[max(0, -offset):]
        n = min(len(x), len(y))
        if n < 10:
            continue
        xor = (x[:n] ^ y[:n]).astype(np.uint32)
        bits = np.unpackbits(xor.view(np.uint8)).sum()
        best = max(best, 1.0 - float(bits) / (32.0 * n))
    return round(best, 3)


def safe_stem(text: str) -> str:
    return re.sub(r"[^\w\-]+", "_", text).strip("_")[:60] or "music"
