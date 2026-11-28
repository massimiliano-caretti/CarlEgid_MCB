"""
A short audition WAV of an instrument: a SoundFont preset or an SFZ instrument playing a few notes.

SoundFont: FluidSynth when it is found (midi.fluidsynth or engine/core/program_paths.which: the PATH, the extra
program folders, the carlegid_tools conda environment) renders a small MIDI file (bank select + program change, the
notes in sequence, then together as a chord) with that SoundFont; without FluidSynth (or with engine "builtin")
CarlEgid's own sample player plays the preset's 16-bit samples (not the .sf3 compressed ones).
SFZ: always CarlEgid's sample player (FluidSynth does not read SFZ): for each note the region whose key / velocity
range contains it, its sample (WAV / AIFF read directly, other formats through ffmpeg) resampled from its root key,
looped when the region says so, with a short release.

The sample player is deliberately simple (no filters, envelopes or modulators): it lets one hear which sounds an
instrument holds, not how a full synthesizer would render them; the result says which engine played.
"""

from __future__ import annotations

import struct
import wave
from pathlib import Path

import numpy as np

from engine.formats.audio import AudioError

DEFAULT_NOTES = (60, 64, 67, 72)
DRUM_NOTES = (36, 38, 42, 46, 49)
NOTE_SECONDS = 0.6
RELEASE_S = 0.15
MAX_NOTES = 32


def parse_notes(values, drums: bool = False) -> list[int]:
    from engine.formats.audio.sfz import note_number

    if not values:
        return list(DRUM_NOTES if drums else DEFAULT_NOTES)
    items = values if isinstance(values, (list, tuple)) else str(values).replace(",", " ").split()
    notes = [note_number(str(item)) for item in items][:MAX_NOTES]
    if not notes:
        raise AudioError("no notes to play")
    return notes


def timeline(notes: list[int], seconds: float, chord: bool = True) -> list[tuple[float, float, int]]:
    """(start, length, note): the notes one after the other, then (when more than one) all together."""
    step = min(NOTE_SECONDS, seconds / (len(notes) + (2 if chord and len(notes) > 1 else 0)))
    events = [(index * step, step * 0.95, note) for index, note in enumerate(notes)]
    if chord and len(notes) > 1:
        start = len(notes) * step
        events += [(start, max(step * 2, seconds - start - RELEASE_S), note) for note in notes]
    return events


# ---------------------------------------------------------------------------
# FluidSynth
# ---------------------------------------------------------------------------

def midi_bytes(events: list[tuple[float, float, int]], program: int, bank: int, velocity: int = 100) -> bytes:
    """A type-0 MIDI file at 120 BPM (480 ticks a beat = 960 a second): bank select, program change, the notes."""
    from engine.formats.midi.smf import vlq_bytes

    channel = 9 if bank == 128 else 0
    ticks = 960
    messages: list[tuple[int, bytes]] = []
    if channel != 9:
        messages += [(0, bytes([0xB0 | channel, 0, bank & 0x7F])), (0, bytes([0xB0 | channel, 32, 0]))]
    messages.append((0, bytes([0xC0 | channel, program & 0x7F])))
    for start, length, note in events:
        messages.append((int(start * ticks) + 1, bytes([0x90 | channel, note, velocity])))
        messages.append((int((start + length) * ticks) + 1, bytes([0x80 | channel, note, 0])))
    messages.sort(key=lambda item: (item[0], item[1][0] & 0xF0 == 0x90))
    body = b"\0\xff\x51\x03" + (500000).to_bytes(3, "big")
    last = 0
    for tick, message in messages:
        body += vlq_bytes(tick - last) + message
        last = tick
    body += vlq_bytes(int(0.3 * ticks)) + b"\xff\x2f\x00"
    return b"MThd" + struct.pack(">IHHH", 6, 0, 1, 480) + b"MTrk" + struct.pack(">I", len(body)) + body


def render_fluidsynth(program: str, soundfont: Path, midi_path: Path, target: Path, rate: int, timeout_s: float,
                      prefix: list[str] | None) -> None:
    from engine.formats.midi.render import render_with_fluidsynth

    ok, output = render_with_fluidsynth(program, soundfont, midi_path, target, rate, timeout_s, prefix)
    if not ok:
        target.unlink(missing_ok=True)
        raise AudioError(f"FluidSynth failed: {output.strip()[-400:] or 'no output'}")


# ---------------------------------------------------------------------------
# CarlEgid's sample player
# ---------------------------------------------------------------------------

class Voice:
    """One sample with its root key, rate and loop (in frames of `data`)."""

    def __init__(self, data: np.ndarray, rate: float, root: int, loop: tuple[int, int] | None, cents: int = 0):
        self.data, self.rate, self.root, self.loop, self.cents = data, rate, root, loop, cents


def play(voices_for, events: list[tuple[float, float, int]], rate: int, seconds: float) -> np.ndarray:
    """Mixes the notes: voices_for(note) -> list of Voice (layers / stereo halves are summed)."""
    total = int((seconds + RELEASE_S + 0.1) * rate)
    mix = np.zeros(total, dtype=np.float32)
    release = int(RELEASE_S * rate)
    for start, length, note in events:
        for voice in voices_for(note):
            if voice.data.size < 2:
                continue
            step = 2 ** ((note - voice.root) / 12 + voice.cents / 1200) * voice.rate / rate
            held = int(length * rate)
            count = held + release
            position = np.arange(count, dtype=np.float64) * step
            if voice.loop and voice.loop[1] - voice.loop[0] > 2:
                low, high = voice.loop
                beyond = position >= high
                position[beyond] = low + np.mod(position[beyond] - low, high - low)
            else:
                count = min(count, int((voice.data.size - 1) / step))
                position = position[:count]
            if count <= 0:
                continue
            index = position.astype(np.int64)
            fraction = (position - index).astype(np.float32)
            index = np.minimum(index, voice.data.size - 2)
            wave_part = voice.data[index] * (1 - fraction) + voice.data[index + 1] * fraction
            envelope = np.ones(count, dtype=np.float32)
            if count > held:
                envelope[held:] = np.linspace(1, 0, count - held, dtype=np.float32)
            first = int(start * rate)
            last = min(total, first + count)
            mix[first:last] += (wave_part * envelope)[:last - first]
    peak = float(np.max(np.abs(mix))) if mix.size else 0.0
    if peak > 0:
        mix *= 0.89 / peak
    return mix


def write_wav(samples: np.ndarray, target: Path, rate: int) -> None:
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2")
    with wave.open(str(target), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm.tobytes())


def soundfont_voices(font, preset, velocity: int = 100):
    """voices_for(note) of a SoundFont preset through its 16-bit samples (cached per sample)."""
    from engine.formats.audio.soundfont import preset_samples, sample_frames

    entries = preset_samples(font, preset)
    if not entries:
        raise AudioError(f"preset {preset.name} plays no sample")
    if all(sample.compressed for _p, _z, sample in entries):
        raise AudioError("the samples are Ogg-compressed (SF3): FluidSynth is needed to play them")
    cache: dict[int, np.ndarray] = {}

    def voices_for(note: int) -> list[Voice]:
        found = []
        for preset_zone, zone, sample in entries:
            key_low = max(zone.key_range[0], preset_zone.key_range[0])
            key_high = min(zone.key_range[1], preset_zone.key_range[1])
            vel_low = max(zone.vel_range[0], preset_zone.vel_range[0])
            vel_high = min(zone.vel_range[1], preset_zone.vel_range[1])
            if not (key_low <= note <= key_high and vel_low <= velocity <= vel_high) or sample.compressed:
                continue
            if sample.kind & 2 and any(s.kind & 4 for _a, _b, s in entries):
                continue                                    # a stereo pair: the left half is enough for mono
            if sample.index not in cache:
                cache[sample.index] = sample_frames(font, sample)
            loop = (sample.loop_start - sample.start, sample.loop_end - sample.start) if zone.loop_mode in (1, 3) else None
            root = zone.root_key if zone.root_key is not None else sample.pitch if sample.pitch <= 127 else 60
            found.append(Voice(cache[sample.index], sample.rate or 44100, root, loop,
                               zone.tune_cents + preset_zone.tune_cents - sample.correction))
        return found[:4]

    return voices_for


def sfz_voices(instrument, load_sample, velocity: int = 100):
    """voices_for(note) of an SFZ instrument; load_sample(path) -> (float32 mono, rate)."""
    cache: dict[Path, tuple[np.ndarray, float]] = {}
    missing: set[str] = set()

    def voices_for(note: int) -> list[Voice]:
        found = []
        for region in instrument.regions:
            if not region.contains(note, velocity) or not region.sample or region.sample.startswith("*"):
                continue
            trigger = region.opcodes.get("trigger", "attack").lower()
            if trigger not in ("attack", "first", "legato"):
                continue
            path = instrument.sample_path(region)
            if not path.is_relative_to(instrument.path.parent.resolve()) or not path.is_file():
                missing.add(region.sample)
                continue
            if path not in cache:
                cache[path] = load_sample(path)
            data, rate = cache[path]
            loop = None
            mode = region.opcodes.get("loop_mode", "").lower()
            if mode in ("loop_continuous", "loop_sustain") and "loop_end" in region.opcodes:
                try:
                    loop = (int(region.opcodes.get("loop_start", 0)), int(region.opcodes["loop_end"]))
                except ValueError:
                    loop = None
            try:
                cents = int(float(region.opcodes.get("transpose", 0)) * 100 + float(region.opcodes.get("tune", 0)))
            except ValueError:
                cents = 0
            found.append(Voice(data, rate, region.root, loop, cents))
            if len(found) >= 2:                              # round robins / layers: the first two
                break
        return found

    voices_for.missing = missing
    return voices_for
