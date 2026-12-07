"""
The mouth's track for one stretch of the voice: the five viseme channels (phonemes.CHANNELS) RATE frames a second.

  FROM THE PHONEMES when they are known: told by the voice (Kokoro: each phoneme's duration), else the text's
  phonemes (espeak-ng) placed on the audio by forced alignment (align.py). Each segment's shape is mixed with its
  neighbours' by the dominance model of coarticulation (Cohen & Massaro 1993): every segment pulls each channel toward
  its target with a strength that fades with the time from the segment, more slowly BEFORE it (anticipation: the lips
  get ready for the next sound 50..100 ms ahead, rounding up to ~200 ms, Benguerel & Cowan 1974; Bell-Berti & Harris
  1982) than after it (carry-over). The jaw opens more on louder syllables (the loudness modulates it).
  FROM THE AUDIO ALONE otherwise: the formants and the spectrum's balance (features.py) read the jaw from F1, spread
  from a high F2, rounding from a low one, the lip-to-teeth fricative and the nasal murmur (the approach of the
  audio-driven lip-sync tools, e.g. Rhubarb Lip Sync's acoustic mouth classes, with continuous channels).
  THEN, both: lips pressed close the jaw (no open mouth while m b p are said) and a lip on the teeth half closes it;
  every channel eased with a fast attack and a slower release (ATTACK_S, RELEASE_S: a mouth shapes a sound quickly and
  relaxes slowly), the attack's lag given back by moving the track earlier by LEAD_S.

  build(samples, sample_rate, text, language, timings) -> Track
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

from engine.integrations.lipsync import align, features, phonemes

RATE = 100                         # frames a second (the avatar's lip-sync rate, engine/integrations/avatar_photo.py)
ANTICIPATION_S = 0.045             # a segment's pull fades over this before it (time constant)...
ROUND_ANTICIPATION_S = 0.09        # ...rounding over longer (it starts on the consonants before a rounded vowel)
CARRY_S = 0.03                     # ...and over this after it
HOLD = 2.0                         # a segment's pull inside its own time (it owns its sound; neighbours shade its edges)
ATTACK_S, RELEASE_S = 0.01, 0.025  # easing toward a stronger / weaker channel value
LEAD_S = 0.02                      # the track moved this much earlier: the easing's lag, here and in the avatar (measured)
OPEN_GAIN = 1.5                    # the jaw's targets scaled: /a/ opens on average as much as the loudness opened it
GAP_CLOSURE = 0.55                 # audio alone: how far the lips close in a stop's quiet gap inside speech
SILENCE_FRAMES = 9                 # ~90 ms of silence around a frame: the mouth at rest there
LOUDNESS = 0.4                     # share of the jaw's opening that follows the loudness (stress, emphasis)
DIP_FRAMES = 6                     # guessed (aligned) closures need the audio to dip under its loudest within 60 ms...
DIP = (0.0, 0.06)                  # ...by this much (energy units: 0.06 = 2.7 dB) to shut fully: no lips shut on a vowel
ALIGNED_LABIAL_PAD_S = 0.03        # the aligner errs by ~20 ms (median): an aligned labial held this much longer


@dataclass
class Track:
    channels: dict[str, list[float]]           # name -> one value a frame, RATE a second
    source: str                                # "phonemes" (told by the voice), "aligned" (text on the audio), "audio"
    segments: list[tuple[float, float, str]] = field(default_factory=list)
    ms: float = 0.0                            # time it took to build

    def sliced(self, start_s: float) -> dict[str, list[float]]:
        first = max(0, int(round(start_s * RATE)))
        return {name: values[first:] for name, values in self.channels.items()}


def _dominance(segs: list[tuple[float, float, str]], count: int) -> np.ndarray:
    """(frames, 5) channels from the segments by the dominance model."""
    t = (np.arange(count) + 0.5) / RATE
    starts = np.array([s for s, _, _ in segs])[:, None]
    ends = np.array([e for _, e, _ in segs])[:, None]
    shapes = np.array([phonemes.targets(symbol)[0] for _, _, symbol in segs])            # (S, 5)
    weights = np.array([phonemes.targets(symbol)[1] for _, _, symbol in segs])           # (S, 5)
    before = np.clip(starts - t[None, :], 0, None)                                      # (S, T)
    after = np.clip(t[None, :] - ends, 0, None)
    out = np.zeros((count, len(phonemes.CHANNELS)))
    for c in range(len(phonemes.CHANNELS)):
        ahead = ROUND_ANTICIPATION_S if phonemes.CHANNELS[c] == "round" else ANTICIPATION_S
        inside = (before == 0) & (after == 0)
        pull = weights[:, c:c + 1] * np.where(inside, HOLD, np.exp(-before / ahead - after / CARRY_S))   # (S, T)
        out[:, c] = (pull * shapes[:, c:c + 1]).sum(axis=0) / (pull.sum(axis=0) + 1e-6)
    return out


def _ramp(x: np.ndarray, low: float, high: float) -> np.ndarray:
    return np.clip((x - low) / (high - low), 0.0, 1.0)


def _from_audio(f: dict[str, np.ndarray]) -> np.ndarray:
    ramp = _ramp

    speech = ramp(f["energy"], 0.18, 0.5)
    voiced = ramp(f["voiced"], 0.35, 0.8)
    jaw = 0.25 + 0.75 * ramp(f["f1"], 280.0, 760.0)
    out = np.zeros((len(speech), len(phonemes.CHANNELS)))
    out[:, 0] = speech * (voiced * jaw + (1 - voiced) * 0.18)
    out[:, 1] = speech * voiced * ramp(f["f2"], 1650.0, 2300.0) * 0.8
    out[:, 2] = speech * voiced * ramp(-f["f2"], -1250.0, -800.0) * 0.8
    murmur = voiced * ramp(f["nasal"], 0.6, 0.85) * ramp(f["energy"], 0.35, 0.6) * (1 - ramp(f["f1"], 350.0, 500.0))
    # a short quiet gap inside speech is a stop's closure (the lips meet for p and b; for t, d, k the jaw shuts)
    around = np.convolve(f["energy"], np.ones(17) / 17, mode="same")
    gap = ramp(around, 0.45, 0.65) * (1 - ramp(f["energy"], 0.12, 0.35))
    out[:, 3] = np.maximum(0.6 * murmur, GAP_CLOSURE * gap)
    fricative = (1 - voiced) * np.exp(-0.5 * ((f["energy"] - 0.4) / 0.15) ** 2) * np.exp(-0.5 * ((f["high"] - 0.5) / 0.2) ** 2)
    out[:, 4] = 0.7 * fricative
    return out


def _eased(values: np.ndarray) -> np.ndarray:
    up, down = 1 - np.exp(-1 / (RATE * ATTACK_S)), 1 - np.exp(-1 / (RATE * RELEASE_S))
    out = np.empty_like(values)
    state = np.zeros(values.shape[1])
    for i, row in enumerate(values):
        state = state + (row - state) * np.where(row > state, up, down)
        out[i] = state
    lead = int(round(LEAD_S * RATE))
    return np.vstack([out[lead:], np.repeat(out[-1:], lead, axis=0)]) if lead and len(out) > lead else out


def _shaped(raw: np.ndarray) -> np.ndarray:
    """Physical limits: pressed lips shut the jaw, a lip on the teeth nearly; spread and round exclude each other."""
    out = raw.copy()
    out[:, 0] *= (1 - out[:, 3]) * (1 - 0.6 * out[:, 4])
    both = np.minimum(out[:, 1], out[:, 2])
    out[:, 1] -= both
    out[:, 2] -= both
    return np.clip(out, 0.0, 1.0)


def _segments(text: str | None, language: str | None, timings: dict | None,
              f: dict[str, np.ndarray]) -> tuple[list, str]:
    if timings and timings.get("phonemes") and timings.get("durations"):
        found = phonemes.segments(str(timings["phonemes"]), list(timings["durations"]), float(timings.get("start", 0.0)))
        if found:
            return found, "phonemes"
    ipa = phonemes.phonemize(text or "", language) if text else None
    if ipa:
        found = align.align(phonemes.expand(ipa), f, RATE)
        if found:
            return found, "aligned"
    return [], "audio"


def build(samples: np.ndarray, sample_rate: int, text: str | None = None, language: str | None = None,
          timings: dict | None = None) -> Track:
    started = time.perf_counter()
    f = features.frames(samples, sample_rate, RATE)
    count = len(f["energy"])
    segs, source = _segments(text, language, timings, f)
    if segs:
        if source == "aligned":                # the aligner's boundaries err by ~20 ms: a labial's lips held a little longer
            segs = [(s - ALIGNED_LABIAL_PAD_S, e + ALIGNED_LABIAL_PAD_S, sym)
                    if sym in phonemes.BILABIALS or sym in phonemes.LABIODENTALS else (s, e, sym) for s, e, sym in segs]
        raw = _dominance(segs, count)
        if source == "aligned":                # guessed timings: no shut lips over a loud open vowel the audio hears
            e = f["energy"]
            reach = DIP_FRAMES
            padded = np.pad(e, reach, mode="edge")
            around = np.max([padded[k:k + len(e)] for k in range(2 * reach + 1)], axis=0)
            raw[:, 3] *= _ramp(around - e, *DIP)
        loud = np.convolve(f["energy"], np.ones(5) / 5, mode="same")
        raw[:, 0] *= OPEN_GAIN * ((1 - LOUDNESS) + LOUDNESS * loud)
        # silence is silence: a duration that outlasts the sound (a voice's last phoneme, an alignment error) rests
        heard = np.convolve(f["energy"], np.ones(SILENCE_FRAMES) / SILENCE_FRAMES, mode="same")
        raw *= np.clip((heard - 0.04) / 0.2, 0.0, 1.0)[:, None]
    else:
        raw = _from_audio(f)
    track = _eased(_shaped(raw))
    channels = {name: np.round(track[:, c], 3).tolist() for c, name in enumerate(phonemes.CHANNELS)}
    return Track(channels, source, segs, round((time.perf_counter() - started) * 1000, 2))


__all__ = ["RATE", "Track", "build"]
