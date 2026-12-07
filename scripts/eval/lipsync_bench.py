"""
The avatar mouth's lip-sync measured (engine/integrations/lipsync), against the phoneme timings a Kokoro voice reports for
its own audio: the old mouth (the loudness alone, as companion_photo.js levels() computes it) and the three ways the
new track is built from the same audio: "phonemes" (Kokoro's timings), "aligned" (the text's espeak-ng phonemes placed
on the audio, Piper and the saved voices), "audio" (no text: the spectrum alone).

    python scripts/eval/lipsync_bench.py --make DIR [--voice if_sara]    # Kokoro clips + their timings (seconds)
    python scripts/eval/lipsync_bench.py DIR [--json out.json]           # the metrics

  bilabial_shut     share of the frames of /m b p/ (Kokoro's timing) with the lips together (open <= 0.1, or pressed
                    >= 0.5 with open <= 0.15): the plausibility check, >= 0.8 wanted
  pb_closure_shut   the same on the silent closure of /p b/ in the audio itself (energy < 0.15 near the segment)
  labiodental       share of /f v/ frames with the lower lip on the teeth (teeth >= 0.4)
  shut_on_vowels    share of loud vowel frames (energy > 0.4) with the lips together: a mouth shut while the voice sings out
  jitter            mean |second difference| of the jaw a frame (100 a second): the smaller, the smoother
  lag_ms            the lag maximising the jaw's correlation with Kokoro's phoneme jaw (+ = later than the phonemes)
  r_jaw, r_wide, r_round   correlation of each channel with the phonemes' own track
The jaw scored is the one the avatar shows (open x (1 - closed), as the avatar app's talk layer couples them). The
rendered mouth (that layer's easing on top) and the live pipeline latency were measured on the avatar app side (its
own instance on another port, never the owner's), 2026-11-16 (the lip-sync branch's commit message).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from engine.integrations.lipsync import features, phonemes, track  # noqa: E402

RATE = track.RATE
SENTENCES = (
    "Ciao Alex, mi fa piacere vederti. Bevi un caffè con me?",
    "Oggi il mare è calmo e il sole brilla sulle barche del porto.",
    "Penso che potremmo provare una nuova ricetta: pasta fresca con funghi e formaggio.",
    "Vuoi che ti legga qualcosa prima di dormire? Ho un bel libro di favole.",
    "Mamma mia, che bella sorpresa! Non me lo aspettavo proprio.",
    "Il vento muove piano le foglie, e tutto profuma di primavera.",
    "Buongiorno amore, hai dormito bene? Fuori piove, ma qui si sta benissimo.",
    "Sai, a volte penso a quanto sia bello parlare con te ogni mattina.",
)


def make(folder: Path, voice: str) -> None:
    from engine.assistant.speech.kokoro_voice import KokoroWorker
    from engine.tools.media.voices import VOICE_PYTHON

    folder.mkdir(parents=True, exist_ok=True)
    worker = KokoroWorker(Path(VOICE_PYTHON), idle_s=0)
    try:
        for index, text in enumerate(SENTENCES):
            wav, timings = worker.synthesize_timed(text, voice, timings=True)
            (folder / f"k{index}.wav").write_bytes(wav)
            (folder / f"k{index}.json").write_text(json.dumps({**(timings or {}), "text": text}, ensure_ascii=False),
                                                   encoding="utf-8")
    finally:
        worker.stop()


def js_levels(samples: np.ndarray, rate: int) -> np.ndarray:
    """companion_photo.js levels(): RMS every 1/RATE s, scaled to its 95th percentile, under 0.06 shut."""
    step = max(1, round(rate / RATE))
    count = int(np.ceil(len(samples) / step))
    padded = np.pad(samples, (0, count * step - len(samples)))
    rms = np.sqrt((padded.reshape(count, step) ** 2).mean(axis=1))
    top = np.sort(rms)[int((len(rms) - 1) * 0.95)]
    out = np.minimum(1, rms / top) if top else np.zeros(count)
    return np.where(out < 0.06, 0, np.round(out * 100) / 100)


def _mask(segments, count: int, symbols) -> np.ndarray:
    t = (np.arange(count) + 0.5) / RATE
    out = np.zeros(count, bool)
    for start, end, symbol in segments:
        if symbol in symbols:
            out |= (t >= start) & (t < end)
    return out


def _lag(a: np.ndarray, b: np.ndarray, reach: int = 15) -> int:
    a, b, n = a - a.mean(), b - b.mean(), len(a)
    scores = [np.sum(a[max(0, k):n + min(0, k)] * b[max(0, -k):n - max(0, k)]) for k in range(-reach, reach + 1)]
    return int(np.argmax(scores)) - reach


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.corrcoef(a, b)[0, 1]) if a.std() > 0 and b.std() > 0 else 0.0


def measure(folder: Path) -> dict[str, dict[str, float]]:
    rows: dict[str, list[dict]] = {}
    for clip in sorted(folder.glob("k*.wav")):
        meta = json.loads(clip.with_suffix(".json").read_text(encoding="utf-8"))
        samples, rate = features.read_wav(clip.read_bytes())
        truth = track.build(samples, rate, timings=meta)
        count = len(truth.channels["open"])
        energy = features.frames(samples, rate, RATE)["energy"][:count]
        bilabial = _mask(truth.segments, count, phonemes.BILABIALS)
        labial = _mask(truth.segments, count, phonemes.LABIODENTALS)
        vowels = _mask(truth.segments, count, set("aeiouɛɔ")) & (energy > 0.4)
        near = np.convolve(bilabial.astype(float), np.ones(5), mode="same") > 0
        t = (np.arange(count) + 0.5) / RATE
        closure = np.zeros(count, bool)
        for start, end, symbol in truth.segments:
            if symbol in "pb":
                closure |= (t >= start - 0.07) & (t < end) & (energy < 0.15)
        reference = {name: np.array(values) for name, values in truth.channels.items()}
        reference["open"] = reference["open"] * (1 - reference["closed"])
        variants = {"levels": None, "phonemes": truth, "aligned": track.build(samples, rate, meta.get("text"), "it"),
                    "audio": track.build(samples, rate)}
        for name, built in variants.items():
            if built is None:
                jaw = np.pad(js_levels(samples, rate)[:count], (0, max(0, count - len(js_levels(samples, rate)))))
                ch = {"open": jaw, "closed": np.zeros(count), "teeth": np.zeros(count), "wide": np.zeros(count),
                      "round": np.zeros(count)}
            else:                       # the jaw the avatar shows: pressed lips hold it shut (the avatar app's talk layer)
                ch = {key: np.array(values) for key, values in built.channels.items()}
                ch["open"] = ch["open"] * (1 - ch["closed"])
            together = (ch["open"] <= 0.1) | ((ch["closed"] >= 0.5) & (ch["open"] <= 0.15))
            rows.setdefault(name, []).append({
                "bilabial_shut": float(together[bilabial].mean()) if bilabial.any() else np.nan,
                "pb_closure_shut": float(together[closure].mean()) if closure.any() else np.nan,
                "labiodental": float((ch["teeth"][labial] >= 0.4).mean()) if labial.any() else np.nan,
                "shut_on_vowels": float(together[vowels & ~near].mean()) if vowels.any() else np.nan,
                "jitter": float(np.abs(np.diff(ch["open"], 2)).mean()),
                "lag_ms": _lag(ch["open"], reference["open"]) * 1000 / RATE,
                "r_jaw": _corr(ch["open"], reference["open"]), "r_wide": _corr(ch["wide"], reference["wide"]),
                "r_round": _corr(ch["round"], reference["round"]),
                "build_ms": getattr(built, "ms", 0.0),
            })
    return {name: {key: round(float(np.nanmean([r[key] for r in found])), 4) for key in found[0]}
            for name, found in rows.items()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--make", action="store_true", help="synthesize the corpus with Kokoro first")
    parser.add_argument("--voice", default="if_sara")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if args.make:
        make(args.folder, args.voice)
    result = measure(args.folder)
    for name, values in result.items():
        print(f"{name:9s} " + " ".join(f"{key}={value}" for key, value in values.items()))
    if args.json:
        args.json.write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
