"""
Pictures and sound of a MIDI file.

piano_roll(): a PNG (Pillow): time on x (bar lines from the time signatures), pitch on y (a line at every C, labelled),
one colour per track, drum hits in a band at the bottom, velocity as opacity. At most MAX_DRAWN_NOTES are drawn.

synthesize(): a WAV made by a small numpy synthesizer, for listening only. Each note is additive synthesis with an
ADSR envelope; the timbre follows the General MIDI family of the note's program:
  piano        harmonics decaying faster the higher they are, a slight hammer attack
  plucked      guitars, harp, chromatic percussion, ethnic plucked: bright attack, exponential decay
  bass         low harmonics, a short pluck, sustained body
  strings/pad  strings, ensembles, choir, organ, pads: soft attack, vibrato, sustained, slow release
  lead         brass, reeds, pipes, synth leads: square / sawtooth-like harmonics, moderate attack
  drums        channel 10: kick (falling sine), snare (noise + tone), hi-hats and cymbals (filtered noise), toms
               (falling sines), claps, a short click for the rest
Channel volume (CC7) and expression (CC11) scale the notes; pitch bend and effects are not rendered. The mix is
normalised to -1 dBFS. Identical notes are synthesized once (cache by timbre, pitch, length, sample rate). The
length is bounded by max_seconds (the rest is cut, with a short fade).

render_with_fluidsynth(): the same file through fluidsynth and a SoundFont (.sf2 / .sf3) when both are found: real
instrument samples. Optional: CarlEgid never installs either. fluidsynth_setup() picks them: midi.fluidsynth or the
`fluidsynth` program (PATH, tools.extra_program_dirs, the carlegid_tools conda environment: engine/core/program_paths),
midi.soundfont or the best SoundFont of the usual folders; with midi.synth = builtin the built-in synthesizer always
renders.
"""

from __future__ import annotations

import bisect
import subprocess
import wave
from functools import lru_cache
from pathlib import Path

import numpy as np

from engine.core.platform import processes
from engine.formats.midi import smf
from engine.formats.midi.analysis import Analysis, analyse
from engine.formats.midi.theory import DRUM_CHANNEL, note_name

MAX_DRAWN_NOTES = 30000
MAX_SYNTH_NOTES = 40000
TRACK_COLOURS = ((66, 133, 244), (234, 67, 53), (52, 168, 83), (251, 188, 5), (171, 71, 188), (0, 172, 193),
                 (255, 112, 67), (124, 179, 66), (92, 107, 192), (240, 98, 146), (141, 110, 99), (38, 166, 154))


# ---------------------------------------------------------------------------
# Piano roll
# ---------------------------------------------------------------------------

def piano_roll(midi: smf.MidiFile, target: Path, width: int = 1000, height: int = 420,
               analysis: Analysis | None = None) -> Path:
    from PIL import Image, ImageDraw

    result = analysis or analyse(midi)
    timing = result.timing
    width, height = max(200, min(4000, int(width))), max(120, min(2000, int(height)))
    image = Image.new("RGB", (width, height), (250, 250, 250))
    draw = ImageDraw.Draw(image, "RGBA")
    left, right, top = 40, 8, 8
    notes = result.notes[:MAX_DRAWN_NOTES]
    has_drums = any(n.drums for n in notes)
    drum_band = 36 if has_drums else 0
    bottom = height - 8 - drum_band
    pitched = [n.pitch for n in notes if not n.drums]
    low, high = (min(pitched) - 2, max(pitched) + 2) if pitched else (48, 72)
    if high - low < 24:
        middle = (high + low) // 2
        low, high = middle - 12, middle + 12
    total = max(timing.seconds(result.end_tick), 1e-3)
    x_of = lambda tick: left + (width - left - right) * timing.seconds(tick) / total  # noqa: E731
    row = (bottom - top) / (high - low + 1)
    y_of = lambda pitch: bottom - (pitch - low + 1) * row  # noqa: E731
    # C lines with their names
    for pitch in range(low, high + 1):
        if pitch % 12 == 0:
            y = y_of(pitch) + row
            draw.line([(left, y), (width - right, y)], fill=(200, 200, 200))
            draw.text((2, y - 10), note_name(pitch), fill=(90, 90, 90))
    # bar lines (one every `every` bars, so that at most ~200 are drawn)
    if result.end_tick:
        every = max(1, result.end_tick // timing.bar_ticks(timing.signatures[0][1]) // 200)
        starts = [t for t, _ in timing.signatures]
        tick, bar = 0, 0
        while tick <= result.end_tick and bar < 200000:
            if bar % every == 0:
                x = x_of(tick)
                draw.line([(x, top), (x, height - 8)], fill=(225, 225, 225))
            tick += timing.bar_ticks(timing.signatures[bisect.bisect_right(starts, tick) - 1][1])
            bar += 1
    if has_drums:
        draw.rectangle([left, bottom + 4, width - right, height - 8], fill=(238, 238, 238))
        draw.text((2, bottom + 6), "drums", fill=(90, 90, 90))
    for note in notes:
        colour = TRACK_COLOURS[note.track % len(TRACK_COLOURS)]
        alpha = 110 + int(145 * note.velocity / 127)
        x0, x1 = x_of(note.start), max(x_of(note.end), x_of(note.start) + 1.5)
        if note.drums:
            lane = (note.pitch - 35) % 8
            y0 = bottom + 6 + lane * (drum_band - 6) / 8
            draw.rectangle([x0, y0, x0 + 2, y0 + max(2, (drum_band - 6) / 8 - 1)], fill=(*colour, alpha))
        else:
            y0 = y_of(note.pitch)
            draw.rectangle([x0, y0 + 0.5, x1, y0 + max(1.5, row - 0.5)], fill=(*colour, alpha), outline=(*colour, 255))
    draw.line([(left, top), (left, height - 8)], fill=(150, 150, 150))
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, "PNG")
    return target


# ---------------------------------------------------------------------------
# Synthesizer
# ---------------------------------------------------------------------------

def timbre_of(program: int, channel: int) -> str:
    if channel == DRUM_CHANNEL:
        return "drums"
    family = max(0, min(127, program)) // 8
    if family == 0:
        return "piano"
    if family in (1, 3, 13, 14) or program in (45, 46, 47):     # chromatic perc., guitar, ethnic, percussive, pizzicato/harp/timpani
        return "plucked"
    if family == 4:
        return "bass"
    if family in (2, 5, 6, 11, 12, 15):                        # organ, strings, ensemble, pads, effects
        return "pad"
    return "lead"                                              # brass, reed, pipe, synth lead


# (attack, decay, sustain level, release) in seconds / ratio, harmonic amplitudes, per-harmonic decay (1/s), vibrato
TIMBRES = {
    "piano": ((0.004, 0.0, 1.0, 0.25), (1.0, 0.55, 0.3, 0.18, 0.1, 0.06, 0.04), 1.6, 0.0),
    "plucked": ((0.002, 0.0, 1.0, 0.15), (1.0, 0.6, 0.35, 0.22, 0.12, 0.07), 2.6, 0.0),
    "bass": ((0.006, 0.12, 0.75, 0.08), (1.0, 0.5, 0.22, 0.1), 0.5, 0.0),
    "pad": ((0.12, 0.2, 0.85, 0.45), (1.0, 0.5, 0.33, 0.25, 0.2, 0.16, 0.12, 0.1), 0.0, 5.0),
    "lead": ((0.02, 0.1, 0.8, 0.12), (1.0, 0.05, 0.33, 0.05, 0.2, 0.05, 0.14, 0.05, 0.11), 0.0, 5.5),
}


def _envelope(count: int, held: int, sample_rate: int, adsr: tuple[float, float, float, float]) -> np.ndarray:
    attack, decay, sustain, release = adsr
    a = max(1, int(attack * sample_rate))
    d = int(decay * sample_rate)
    env = np.full(count, sustain, dtype=np.float32)
    env[:min(a, count)] = np.linspace(0, 1, a, endpoint=False, dtype=np.float32)[:count]
    if d and a < count:
        stop = min(a + d, count)
        env[a:stop] = np.linspace(1, sustain, d, endpoint=False, dtype=np.float32)[:stop - a]
    if held < count:
        level = env[held - 1] if held > 0 else 0.0
        env[held:] = np.linspace(level, 0, count - held, dtype=np.float32)
    return env


def _note_wave(timbre: str, pitch: int, held: int, sample_rate: int) -> np.ndarray:
    """One note; short ones (the usual case, often repeated) come from a cache, long ones are made each time."""
    if held <= 4 * sample_rate:
        return _cached_note_wave(timbre, pitch, held, sample_rate)
    return _make_note_wave(timbre, pitch, held, sample_rate)


@lru_cache(maxsize=1024)
def _cached_note_wave(timbre: str, pitch: int, held: int, sample_rate: int) -> np.ndarray:
    return _make_note_wave(timbre, pitch, held, sample_rate)


def _make_note_wave(timbre: str, pitch: int, held: int, sample_rate: int) -> np.ndarray:
    adsr, harmonics, harmonic_decay, vibrato = TIMBRES[timbre]
    release = int(adsr[3] * sample_rate)
    count = held + release
    t = np.arange(count, dtype=np.float32) / sample_rate
    frequency = 440.0 * 2 ** ((pitch - 69) / 12)
    phase = 2 * np.pi * frequency * t
    if vibrato:
        depth = 0.004 * np.minimum(1.0, t / 0.4)                  # vibrato fades in
        phase = phase + (depth * frequency / vibrato) * np.sin(2 * np.pi * vibrato * t) * 2 * np.pi
    wave_ = np.zeros(count, dtype=np.float32)
    for number, amplitude in enumerate(harmonics, start=1):
        if frequency * number >= sample_rate / 2 - 200:
            break
        stretch = 1 + 0.0004 * (number - 1) ** 2 if timbre == "piano" else 1.0     # slight piano inharmonicity
        partial = amplitude * np.sin(number * stretch * phase)
        if harmonic_decay:
            partial = partial * np.exp(-harmonic_decay * (0.6 + 0.4 * number) * t * (1 + frequency / 880))
        wave_ += partial.astype(np.float32)
    if timbre == "bass":
        wave_ += 0.3 * np.sin(phase / 2).astype(np.float32) * np.exp(-3 * t)    # a little sub-octave body
    wave_ *= _envelope(count, held, sample_rate, adsr)
    peak = float(np.max(np.abs(wave_))) or 1.0
    return (wave_ / peak).astype(np.float32)


def _drum_category(pitch: int) -> str:
    if pitch in (35, 36):
        return "kick"
    if pitch in (38, 40):
        return "snare"
    if pitch in (37, 75, 76, 77):
        return "click"
    if pitch in (39,):
        return "clap"
    if pitch in (42, 44, 54, 69, 70, 80, 81):
        return "hat"
    if pitch == 46:
        return "open_hat"
    if pitch in (49, 51, 52, 53, 55, 57, 59):
        return "cymbal"
    if pitch in (41, 43, 45, 47, 48, 50, 60, 61, 62, 63, 64, 65, 66):
        return "tom"
    return "click"


def _highpass(signal: np.ndarray) -> np.ndarray:
    return np.diff(signal, prepend=signal[:1]).astype(np.float32)


@lru_cache(maxsize=256)
def _drum_wave(pitch: int, sample_rate: int) -> np.ndarray:
    rng = np.random.default_rng(pitch)                             # deterministic noise per drum
    category = _drum_category(pitch)
    lengths = {"kick": 0.35, "snare": 0.22, "clap": 0.25, "hat": 0.07, "open_hat": 0.35, "cymbal": 1.2, "tom": 0.35,
               "click": 0.05}
    count = int(lengths[category] * sample_rate)
    t = np.arange(count, dtype=np.float32) / sample_rate
    noise = rng.uniform(-1, 1, count).astype(np.float32)
    if category == "kick":
        frequency = 50 + 110 * np.exp(-t * 30)
        out = np.sin(2 * np.pi * np.cumsum(frequency) / sample_rate) * np.exp(-t * 9)
    elif category == "tom":
        base = 80 + (pitch - 41) * 12
        frequency = base * (1 + 0.6 * np.exp(-t * 20))
        out = np.sin(2 * np.pi * np.cumsum(frequency) / sample_rate) * np.exp(-t * 10)
    elif category == "snare":
        out = 0.7 * _highpass(noise) * np.exp(-t * 20) + 0.5 * np.sin(2 * np.pi * 185 * t) * np.exp(-t * 25)
    elif category == "clap":
        bursts = sum(np.exp(-np.maximum(0, t - offset) * 60) * (t >= offset) for offset in (0, 0.01, 0.02))
        out = _highpass(noise) * (0.6 * bursts + 0.4 * np.exp(-t * 15))
    elif category in ("hat", "open_hat"):
        out = _highpass(_highpass(noise)) * np.exp(-t * (60 if category == "hat" else 9))
    elif category == "cymbal":
        out = _highpass(noise) * np.exp(-t * 3.5) * 0.7
    else:
        out = _highpass(noise) * np.exp(-t * 80)
    peak = float(np.max(np.abs(out))) or 1.0
    return (out / peak).astype(np.float32)


def _channel_gains(midi: smf.MidiFile) -> dict[int, list[tuple[int, float]]]:
    """Channel -> [(tick, gain)] from volume (CC7) x expression (CC11)."""
    changes: dict[int, list[tuple[int, int, int]]] = {}
    for track in midi.tracks:
        for event in track.events:
            if event.type == "control_change" and event.data[0] in (7, 11):
                changes.setdefault(event.channel, []).append((event.tick, event.data[0], event.data[1]))
    gains: dict[int, list[tuple[int, float]]] = {}
    for channel, items in changes.items():
        volume, expression, out = 100, 127, []
        for tick, controller, value in sorted(items):
            if controller == 7:
                volume = value
            else:
                expression = value
            out.append((tick, (volume / 127) * (expression / 127) / (100 / 127)))
        gains[channel] = out
    return gains


def _gain_at(gains: list[tuple[int, float]] | None, tick: int) -> float:
    """The gain in force at tick (gains sorted by tick); a binary search: files can carry thousands of CC changes."""
    if not gains:
        return 1.0
    index = bisect.bisect_right(gains, (tick, float("inf"))) - 1
    return gains[index][1] if index >= 0 else 1.0


def synthesize(midi: smf.MidiFile, sample_rate: int = 22050, max_seconds: float = 600.0,
               analysis: Analysis | None = None) -> tuple[np.ndarray, bool]:
    """(mono float32 samples in -1..1, truncated) of the file."""
    result = analysis or analyse(midi)
    timing = result.timing
    sample_rate = max(8000, min(96000, int(sample_rate)))
    length_s = min(result.duration_s + 1.2, max_seconds)
    truncated = result.duration_s + 0.05 > max_seconds
    total = max(1, int(length_s * sample_rate))
    mix = np.zeros(total, dtype=np.float32)
    gains = _channel_gains(midi)
    for note in result.notes[:MAX_SYNTH_NOTES]:
        start = int(timing.seconds(note.start) * sample_rate)
        if start >= total:
            continue
        level = (note.velocity / 127) ** 1.4 * _gain_at(gains.get(note.channel), note.start)
        if note.drums:
            sound = _drum_wave(note.pitch, sample_rate) * 0.8
        else:
            held = max(1, int((timing.seconds(note.end) - timing.seconds(note.start)) * sample_rate))
            held = min(held, total)
            # quantise long notes to 10 ms so repeated notes hit the cache
            held = max(1, round(held / (sample_rate // 100)) * (sample_rate // 100))
            sound = _note_wave(timbre_of(note.program, note.channel), note.pitch, held, sample_rate) * 0.35
        stop = min(total, start + len(sound))
        mix[start:stop] += level * sound[:stop - start]
    if truncated:
        fade = min(total, int(0.5 * sample_rate))
        mix[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    peak = float(np.max(np.abs(mix)))
    if peak > 0:
        mix *= 0.89 / peak                                          # -1 dBFS
    _cached_note_wave.cache_clear()                 # up to 1024 note waves of seconds each: not kept between renders
    return mix, truncated


def write_wav(samples: np.ndarray, target: Path, sample_rate: int) -> Path:
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2")
    with wave.open(str(target), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(int(sample_rate))
        handle.writeframes(pcm.tobytes())
    return target


def render_wav(midi: smf.MidiFile, target: Path, sample_rate: int = 22050, max_seconds: float = 600.0,
               analysis: Analysis | None = None) -> tuple[Path, bool]:
    samples, truncated = synthesize(midi, sample_rate, max_seconds, analysis)
    return write_wav(samples, target, sample_rate), truncated


# ---------------------------------------------------------------------------
# fluidsynth (optional)
# ---------------------------------------------------------------------------

def find_fluidsynth(configured: str = "") -> str | None:
    if configured:
        path = Path(configured).expanduser()
        return str(path) if path.is_file() else None
    from engine.core.platform.program_paths import which

    return which("fluidsynth")


def soundfont_path(configured: str) -> Path | None:
    """The configured SoundFont (None when missing); "" = the best one of the usual SoundFont folders, if any."""
    if not configured:
        from engine.core.platform.program_paths import find_soundfont

        return find_soundfont()
    path = Path(configured).expanduser()
    return path if path.is_file() and path.suffix.lower() in (".sf2", ".sf3") else None


def fluidsynth_setup(settings) -> tuple[Path | None, str | None]:
    """(SoundFont, fluidsynth) the listening WAV uses; (None, None) with midi.synth = builtin."""
    if str(getattr(settings, "synth", "auto") or "auto").lower() == "builtin":
        return None, None
    soundfont = soundfont_path(getattr(settings, "soundfont", "") or "")
    program = find_fluidsynth(getattr(settings, "fluidsynth", "") or "") if soundfont else None
    return soundfont, program


def fluidsynth_command(program: str, soundfont: Path, midi_path: Path, target: Path, sample_rate: int) -> list[str]:
    # -n no MIDI input, -i no shell, -F render to a file, -r sample rate, -g gain; the soundfont before the MIDI file
    return [program, "-ni", "-g", "0.6", "-r", str(int(sample_rate)), "-F", str(target), str(soundfont), str(midi_path)]


def render_with_fluidsynth(program: str, soundfont: Path, midi_path: Path, target: Path, sample_rate: int,
                           timeout_s: float, prefix: list[str] | None = None) -> tuple[bool, str]:
    """Runs fluidsynth (wrapped by the sandbox prefix when given); (ok, output)."""
    command = [*(prefix or []), *fluidsynth_command(program, soundfont, midi_path, target, sample_rate)]
    try:
        run = processes.run(command, capture_output=True, timeout=timeout_s, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    output = (run.stdout + run.stderr).decode("utf-8", "replace")[-1500:]
    return run.returncode == 0 and target.is_file() and target.stat().st_size > 44, output
