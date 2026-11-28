"""
A voice that follows a feeling, and a turn that starts without a gap of the machine's own (TODO R15.14,
`personality.voice_prosody`, off by default: off = every synthesis byte-identical). CarlEgid has no synthetic person
and so no mood of the moment: for_request is always the neutral path (None, the natural voice); the mapping
(from_affect) and the clip shaping (shape) stay for a caller that brings its own affect.

SCIENCE
  Vocal expression of affect (Scherer 1986, 2003; Banse & Scherer 1996; the meta-analysis of Juslin & Laukka 2003,
  104 studies): ESTABLISHED, and the cues are mostly carried by ACTIVATION (arousal):
      high arousal (joy, anger, fear)   faster speech rate, higher mean F0, wider F0 variability, louder, fewer and
                                        shorter pauses
      low arousal (sadness, tenderness) slower rate, lower mean F0, narrower F0 range, softer, longer pauses
  Valence is coded more weakly (Juslin & Laukka 2003; Goudbeek & Scherer 2010): a pleasant state is a little faster
  and higher than an unpleasant one of the same arousal. Dominance: the frequency code (Ohala 1984): a lower F0
  signals size and confidence, a higher F0 submission; a small effect.
  Turn-taking (Stivers et al. 2009, ten languages; Heldner & Edlund 2010; Levinson & Torreira 2015): the modal gap
  between the end of one turn and the start of the next is about 0-200 ms; longer gaps are heard as hesitation or a
  dispreferred answer (Kendrick & Torreira 2015). CarlEgid's onset is bounded by the model's latency, so the speech
  engine's part is never to ADD a gap of its own: the silence a TTS voice puts before its first sound (often
  100-300 ms) is cut to ONSET_S.
  Pauses between sentences (Goldman-Eisler 1968; Campione & Veronis 2002): sentence-boundary pauses in fluent speech
  are mostly a few hundred ms; the sentence's trailing silence is set to TAIL_S, shorter with high arousal.

WHAT IS OURS (modelling choices inside the directions above, small on purpose: a voice that swings is a caricature)
  rate    x (1 + RATE_AROUSAL a + RATE_VALENCE v), within 1 +/- MAX_RATE_SHIFT
  pitch   x (1 + PITCH_AROUSAL a + PITCH_VALENCE v - PITCH_DOMINANCE d), within 1 +/- MAX_PITCH_SHIFT (~1 semitone)
  range   Piper's noise_scale (the variance of its prosody prior: how much F0 / energy vary) x (1 + RANGE_AROUSAL a)
  loud    a gain <= 1 (never louder: no clipping) 1 + LOUD_AROUSAL min(a, 0): a low-energy state is softer
  expr    a saved (cloned) voice's expressiveness (Chatterbox's exaggeration) + EXPR_AROUSAL a, in [0, 1]
  pauses  onset silence cut to ONSET_S; trailing silence TAIL_S x (1 - TAIL_AROUSAL a)
  a, v, d = a core affect (each axis in [-1, 1]: the emotion of the moment, not the slower mood).

WHAT THE ENGINES SUPPORT
  Piper    rate (length_scale), pitch (the sample-rate shift of text_to_speech.py), range (noise_scale), pauses,
           loudness
  Kokoro   rate (its speed), pitch (the same shift), pauses, loudness; it has no range control
  saved    expressiveness (Chatterbox; Qwen3-TTS and WhisperSpeech ignore it), pauses, loudness; rate and pitch are
           the clone's own
WHEN: only her own voice (no persona, or the default "assistant" persona: another persona keeps its character, as
voice_style.py), never a preview with explicit speed / pitch / expressiveness, only with an affect to follow.
NOT BUILT: back-channels while the person speaks ("mh", "si"): the speech pipeline is half-duplex (the microphone
is closed while she speaks, transcription after the end of the utterance), so there is no moment to place one.
"""

from __future__ import annotations

import io
import math
import wave
from dataclasses import dataclass
from typing import Any

from engine.core.service_views import SettingsView

RATE_AROUSAL, RATE_VALENCE, MAX_RATE_SHIFT = 0.10, 0.03, 0.12
PITCH_AROUSAL, PITCH_VALENCE, PITCH_DOMINANCE, MAX_PITCH_SHIFT = 0.04, 0.015, 0.015, 0.06
RANGE_AROUSAL, MIN_RANGE, MAX_RANGE = 0.30, 0.7, 1.3
LOUD_AROUSAL, MIN_GAIN = 0.15, 0.85
EXPR_AROUSAL = 0.2
ONSET_S = 0.03                 # the silence kept before her first sound (a plosive's closure needs a few ms)
TAIL_S, TAIL_AROUSAL, MIN_TAIL_S, MAX_TAIL_S = 0.35, 0.35, 0.2, 0.5
SILENCE_FRACTION = 0.02        # a sample is silent below this fraction of the clip's peak...
SILENCE_FLOOR = 0.002          # ...or of the full scale (a near-silent clip is never cut to nothing)
OWN_PERSONAS = ("", "assistant")


@dataclass(frozen=True)
class Prosody:
    """The voice of one moment: multipliers (1 = her natural voice), a gain, the expressiveness shift, the pauses."""
    rate: float = 1.0
    pitch: float = 1.0
    variation: float = 1.0
    gain: float = 1.0
    expressiveness: float = 0.0
    onset_s: float = ONSET_S
    tail_s: float = TAIL_S

    def header(self) -> str:
        """X-Prosody: what was applied, numbers only (never a word of her state)."""
        return (f"rate={self.rate:.3f};pitch={self.pitch:.3f};range={self.variation:.3f};gain={self.gain:.3f};"
                f"onset={self.onset_s:.3f};tail={self.tail_s:.3f}")


def _clip(value: float, low: float, high: float) -> float:
    return min(high, max(low, float(value)))


def from_affect(valence: float, arousal: float, dominance: float = 0.0) -> Prosody:
    """Her core affect (each axis in [-1, 1]) -> the voice of the moment (the table of the module's docstring)."""
    v, a, d = (_clip(x if math.isfinite(x) else 0.0, -1.0, 1.0) for x in (valence, arousal, dominance))
    rate = _clip(1 + RATE_AROUSAL * a + RATE_VALENCE * v, 1 - MAX_RATE_SHIFT, 1 + MAX_RATE_SHIFT)
    pitch = _clip(1 + PITCH_AROUSAL * a + PITCH_VALENCE * v - PITCH_DOMINANCE * d,
                  1 - MAX_PITCH_SHIFT, 1 + MAX_PITCH_SHIFT)
    variation = _clip(1 + RANGE_AROUSAL * a, MIN_RANGE, MAX_RANGE)
    gain = _clip(1 + LOUD_AROUSAL * min(a, 0.0), MIN_GAIN, 1.0)
    tail = _clip(TAIL_S * (1 - TAIL_AROUSAL * a), MIN_TAIL_S, MAX_TAIL_S)
    return Prosody(round(rate, 3), round(pitch, 3), round(variation, 3), round(gain, 3), round(EXPR_AROUSAL * a, 3),
                   ONSET_S, round(tail, 3))


def expressiveness(base: float, prosody: Prosody) -> float:
    """A saved voice's expressiveness with the moment's shift, in [0, 1]."""
    return round(_clip((base if base is not None else 0.5) + prosody.expressiveness, 0.0, 1.0), 3)


# ---------------------------------------------------------------------------
# The clip: its pauses and loudness
# ---------------------------------------------------------------------------

def shape(wav_bytes: bytes, prosody: Prosody) -> tuple[bytes, float]:
    """(the clip with its leading silence cut to onset_s, its trailing silence set to tail_s and the gain applied,
    the seconds removed at the start: the lip-sync timings move by that). 16-bit PCM only; anything else, or a clip
    that is all silence, comes back unchanged."""
    import numpy as np

    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as source:
            params = source.getparams()
            frames = source.readframes(params.nframes)
    except (wave.Error, EOFError):
        return wav_bytes, 0.0
    channels, rate = max(1, params.nchannels), params.framerate
    if params.sampwidth != 2 or rate <= 0 or len(frames) < 2 * channels:
        return wav_bytes, 0.0
    samples = np.frombuffer(frames[:len(frames) - len(frames) % (2 * channels)], dtype="<i2").reshape(-1, channels)
    level = np.abs(samples.astype(np.int32)).max(axis=1)          # per frame, the loudest channel
    threshold = max(int(level.max()) * SILENCE_FRACTION, SILENCE_FLOOR * 32767)
    audible = np.flatnonzero(level > threshold)
    if audible.size == 0:
        return wav_bytes, 0.0
    first, last = int(audible[0]), int(audible[-1])
    start = first - min(first, int(round(prosody.onset_s * rate)))
    body = samples[start:last + 1]
    if prosody.gain < 1.0:
        body = (body.astype(np.float32) * prosody.gain).astype("<i2")
    tail = np.zeros((int(round(prosody.tail_s * rate)), channels), dtype="<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as target:
        target.setnchannels(channels)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(np.concatenate([body.astype("<i2"), tail]).tobytes())
    return buffer.getvalue(), start / rate


# ---------------------------------------------------------------------------
# The request: is it her voice, and how does she feel now
# ---------------------------------------------------------------------------

def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "personality", None), "voice_prosody", False))


def own_voice(persona_id: str | None) -> bool:
    """Her own voice: no persona or the default one; another persona keeps its character (voice_style.py)."""
    return (persona_id or "") in OWN_PERSONAS


def for_request(services: SettingsView, user_id: str | None, owner: bool, persona_id: str | None,
                explicit: bool = False, now: float | None = None) -> Prosody | None:
    """The prosody of this synthesis, None = the natural voice. CarlEgid has no person whose mood the voice could
    follow, so this is always the neutral path (off, another persona, a preview with explicit values alike)."""
    return None


__all__ = ["Prosody", "from_affect", "expressiveness", "shape", "enabled", "own_voice", "for_request", "ONSET_S",
           "TAIL_S"]
