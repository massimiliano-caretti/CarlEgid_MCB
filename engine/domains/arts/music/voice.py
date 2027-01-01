"""
The voice in a recording: range, tessitura, indicative voice type, vibrato, stability, phrases and breaths.

  range        lowest / highest note HELD at least min_hold_s on one semitone (a scoop or a crack is not the range);
               the extremes of any voiced frame are reported apart
  tessitura    the 10th-90th percentile of the voiced time (where the voice spends its time)
  voice type   INDICATIVE only: the usual ranges of the classical voice types (choral / opera references) compared
               with the measured range (overlap / union); timbre, passaggi and comfort decide a real classification,
               which needs a teacher. Ranges from the common references (e.g. the New Grove / choral manuals).
  vibrato      per note of at least VIBRATO_MIN_S: the detrended pitch curve's spectrum; rate = the peak frequency in
               4-8 Hz (usual vocal vibrato), extent = sqrt(2) * standard deviation of the curve in cents (the
               amplitude of a sine); present when the peak holds most of the band's energy and the extent >= 10 cents
  stability    per held note: the standard deviation of the pitch without the vibrato band (a moving average over
               one vibrato cycle), and the drift (cents from the first to the last third)
  phrases      voiced stretches separated by pauses >= PAUSE_S: their lengths (breath support) and the pauses
  Praat        jitter, shimmer and harmonics-to-noise ratio through parselmouth when it is installed
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass

import numpy as np

from engine.formats.midi.theory import note_name
from engine.domains.arts.music import MusicError
from engine.domains.arts.music.notes import SungNote, midi_curve, segment
from engine.domains.arts.music.pitch import PitchTrack

MIN_HOLD_S = 0.25
VIBRATO_MIN_S = 0.6
PAUSE_S = 0.3

# Indicative ranges (MIDI) of the classical voice types: (name, Italian name, low, high)
VOICE_TYPES = (
    ("bass", "basso", 40, 64),                 # E2-E4
    ("baritone", "baritono", 43, 67),          # G2-G4
    ("tenor", "tenore", 48, 72),               # C3-C5
    ("countertenor", "controtenore", 52, 77),  # E3-F5
    ("contralto", "contralto", 53, 77),        # F3-F5
    ("mezzo-soprano", "mezzosoprano", 57, 81), # A3-A5
    ("soprano", "soprano", 60, 84),            # C4-C6
)


@dataclass
class VocalRange:
    low: int
    high: int
    comfortable_low: int
    comfortable_high: int
    lowest_frame: float
    highest_frame: float
    notes_held: int

    @property
    def semitones(self) -> int:
        return self.high - self.low

    def to_dict(self) -> dict:
        return {"lowest_held": note_name(self.low), "highest_held": note_name(self.high),
                "lowest_held_midi": self.low, "highest_held_midi": self.high,
                "span_semitones": self.semitones, "span_octaves": round(self.semitones / 12, 2),
                "tessitura": f"{note_name(self.comfortable_low)}-{note_name(self.comfortable_high)}",
                "tessitura_midi": [self.comfortable_low, self.comfortable_high],
                "extreme_frames": f"{note_name(int(round(self.lowest_frame)))}-"
                                  f"{note_name(int(round(self.highest_frame)))} (any voiced frame, slides included)",
                "notes_held": self.notes_held}


def vocal_range(track: PitchTrack, a4: float = 440.0, min_hold_s: float = MIN_HOLD_S) -> VocalRange:
    notes = [n for n in segment(track, a4) if n.duration >= min_hold_s]
    curve = midi_curve(track, a4)
    voiced = curve[~np.isnan(curve)]
    if not notes or voiced.size == 0:
        raise MusicError(f"no note held for {min_hold_s:.2f} s or more was found: sing (or play) clear, sustained "
                         "notes, one at a time, close to the microphone")
    low = min(n.midi for n in notes)
    high = max(n.midi for n in notes)
    comfortable = np.percentile(voiced, [10, 90])
    return VocalRange(low, high, int(round(comfortable[0])), int(round(comfortable[1])), float(voiced.min()),
                      float(voiced.max()), len(notes))


def voice_types(low: int, high: int) -> list[dict]:
    """The classical voice types ranked by how well their usual range matches [low, high] (indicative only)."""
    ranked = []
    for name, italian, type_low, type_high in VOICE_TYPES:
        overlap = max(0, min(high, type_high) - max(low, type_low))
        union = max(high, type_high) - min(low, type_low)
        ranked.append({"type": name, "italian": italian, "usual_range": f"{note_name(type_low)}-{note_name(type_high)}",
                       "match": round(overlap / union, 3) if union else 0.0})
    ranked.sort(key=lambda item: -item["match"])
    return ranked


def vibrato_of(note: SungNote, hop_s: float) -> dict | None:
    """Rate (Hz) and extent (cents) of the vibrato of a held note, None when the note is too short."""
    frames = note.frames
    if note.duration < VIBRATO_MIN_S or frames.size < int(VIBRATO_MIN_S / hop_s):
        return None
    cents = (frames - frames.mean()) * 100.0
    x = np.arange(cents.size)
    cents = cents - np.polyval(np.polyfit(x, cents, 1), x)              # remove a slow drift
    spectrum = np.abs(np.fft.rfft(cents * np.hanning(cents.size))) ** 2
    freqs = np.fft.rfftfreq(cents.size, hop_s)
    band = (freqs >= 3.0) & (freqs <= 9.0)
    wide = (freqs >= 1.0) & (freqs <= 15.0)
    if not band.any() or spectrum[wide].sum() <= 0:
        return None
    peak = int(np.argmax(np.where(band, spectrum, 0.0)))
    share = float(spectrum[max(0, peak - 1):peak + 2].sum() / spectrum[wide].sum())
    extent = float(np.sqrt(2.0) * cents.std())
    present = share >= 0.35 and extent >= 10.0 and 4.0 <= freqs[peak] <= 8.0
    return {"note": note.name, "start_s": round(note.start, 2), "present": bool(present),
            "rate_hz": round(float(freqs[peak]), 2), "extent_cents": round(extent, 1), "peak_share": round(share, 2)}


def stability_of(note: SungNote, hop_s: float) -> dict:
    cents = note.frames * 100.0
    width = max(1, int(round(0.18 / hop_s)))                             # about one vibrato cycle
    smooth = np.convolve(cents, np.ones(width) / width, mode="valid") if cents.size > width else cents
    third = max(1, cents.size // 3)
    drift = float(np.median(cents[-third:]) - np.median(cents[:third]))
    return {"note": note.name, "start_s": round(note.start, 2), "duration_s": round(note.duration, 2),
            "unsteadiness_cents": round(float(smooth.std()), 1), "drift_cents": round(drift, 1),
            "deviation_cents": round(note.cents, 1)}


def phrases(track: PitchTrack, pause_s: float = PAUSE_S) -> dict:
    voiced = track.voiced
    hop = track.hop_s
    runs, start, silent = [], None, 0
    for index, flag in enumerate(np.append(voiced, False)):
        if flag:
            if start is None:
                start = index
            silent, last = 0, index
        elif start is not None:
            silent += 1
            if silent * hop >= pause_s or index == len(voiced):
                runs.append((start * hop, (last + 1) * hop))
                start, silent = None, 0
    lengths = [end - begin for begin, end in runs if end - begin >= 0.3]
    pauses = [runs[i + 1][0] - runs[i][1] for i in range(len(runs) - 1)]
    return {"phrases": len(lengths), "longest_phrase_s": round(max(lengths), 2) if lengths else 0.0,
            "median_phrase_s": round(float(np.median(lengths)), 2) if lengths else 0.0,
            "median_pause_s": round(float(np.median(pauses)), 2) if pauses else 0.0,
            "phrase_starts_s": [round(begin, 2) for begin, end in runs if end - begin >= 0.3][:40]}


def praat_measures(samples: np.ndarray, rate: float) -> dict | None:
    """Jitter (local, %), shimmer (local, %) and mean HNR (dB) by Praat through parselmouth, when installed."""
    if importlib.util.find_spec("parselmouth") is None:
        return None
    import parselmouth
    from parselmouth.praat import call

    sound = parselmouth.Sound(np.asarray(samples, dtype=np.float64), sampling_frequency=float(rate))
    points = call(sound, "To PointProcess (periodic, cc)", 60, 1400)
    jitter = call(points, "Get jitter (local)", 0, 0, 0.0001, 0.02, 1.3)
    shimmer = call([sound, points], "Get shimmer (local)", 0, 0, 0.0001, 0.02, 1.3, 1.6)
    harmonicity = call(sound, "To Harmonicity (cc)", 0.01, 60, 0.1, 1.0)
    hnr = call(harmonicity, "Get mean", 0, 0)
    return {"jitter_local_percent": round(float(jitter) * 100, 3), "shimmer_local_percent": round(float(shimmer) * 100, 3),
            "hnr_db": round(float(hnr), 2), "by": "Praat (parselmouth)"}


def analyse(track: PitchTrack, a4: float = 440.0, samples: np.ndarray | None = None, rate: float = 0.0) -> dict:
    """The whole voice report of a recording."""
    notes = segment(track, a4)
    held = [n for n in notes if n.duration >= MIN_HOLD_S]
    if not held:
        raise MusicError("no sustained note found: the voice analysis needs sung notes of at least a quarter second")
    vibratos = [v for v in (vibrato_of(n, track.hop_s) for n in held) if v]
    with_vibrato = [v for v in vibratos if v["present"]]
    stability = [stability_of(n, track.hop_s) for n in held]
    report = {
        "pitch_track": track.to_dict(),
        "notes_held": len(held),
        "vibrato": {"notes_checked": len(vibratos), "notes_with_vibrato": len(with_vibrato),
                    "median_rate_hz": round(float(np.median([v["rate_hz"] for v in with_vibrato])), 2)
                    if with_vibrato else None,
                    "median_extent_cents": round(float(np.median([v["extent_cents"] for v in with_vibrato])), 1)
                    if with_vibrato else None,
                    "per_note": vibratos[:30]},
        "stability": {"median_unsteadiness_cents": round(float(np.median([s["unsteadiness_cents"] for s in stability])), 1),
                      "median_abs_drift_cents": round(float(np.median([abs(s["drift_cents"]) for s in stability])), 1),
                      "median_abs_deviation_cents": round(float(np.median([abs(n.cents) for n in held])), 1),
                      "per_note": stability[:40]},
        "phrasing": phrases(track),
        "range": vocal_range(track, a4).to_dict(),
    }
    if samples is not None and rate:
        try:
            measures = praat_measures(samples, rate)
        except Exception as exc:                       # Praat refuses some signals (too short, no periods)
            measures = {"error": f"Praat measures not computed: {exc}"}
        if measures:
            report["praat"] = measures
    return report
